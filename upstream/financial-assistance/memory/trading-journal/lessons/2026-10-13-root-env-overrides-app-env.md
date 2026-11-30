---
title: "The Root .env Wins — dotenv Doesn't Override, Cron Sourcing Order Silently Pins Stale Config"
tags:
  - lesson
  - infrastructure
  - env-hygiene
  - debate-veto
  - llm-fallback
  - config-management
lesson_type: infrastructure
date: 2026-10-13
---

# The Root .env Wins — dotenv Doesn't Override, Cron Sourcing Order Silently Pins Stale Config

## The Lesson
Fixing `OPENCODE_DEBATE_VARIANT=max → xhigh` inside `algo-trading/.env` on 2026-10-12 **did not take effect** in cron runs. The variant trap re-fired on 2026-10-13: the 17:00 engine run fell back to the rule-based debate (`llm_provider_fallback`) and blocked both BUYs (CRS, TILE) as `research_unavailable` — for the second consecutive trading day, same signature.

**Root cause — two layers:**
1. **A second copy of the key.** The ROOT `/home/herbert/financial-assistance/.env` also carries `OPENCODE_DEBATE_VARIANT=max` (stale). `trading-cron.sh` and the AI-team wrapper (`ai-team-common.sh` → `ai_load_env`) source `.env` files with `set -a`, exporting every key into the process environment.
2. **Load order + dotenv semantics.** Bash `source` is last-wins, so the root value lands in the *exported process env*; then `python-dotenv`'s `load_dotenv()` defaults to **`override=False`** — it refuses to replace variables already in `os.environ`. `algo-trading/.env` (the authoritative app config) never got to correct the exported stale value.

Net: the app's own config file was silently demoted to a no-op for any key that existed in the ambient environment.

## Why It Matters
- **A fix that looks done isn't done until the process env agrees.** Yesterday's fix was verified interactively (fresh shell, no ambient var) — but cron had already exported `max` from the root `.env` before Python started.
- **Config duplication is the failure mode.** Two `.env` files with the same key is a precedence hazard; the effective value depends on which file gets sourced first in whichever wrapper is running.
- **The blast radius is the only BUY gate.** The debate veto is the last quality filter before capital moves; a silent config fallback converts it into a rule-based heuristic that skews permissive on score-driven signals (see [[lessons/2026-10-12-debate-fallback-flips-verdict]]).

## Rule
> **For every config key, exactly one file owns it, and `.env` loaders in the app must be authoritative over ambient env (`override=True`).** If a wrapper sources a config file into the environment, it must not source keys the app owns. Verify env-effective values by running the *real* entry point (`python main.py`), never by reading the file.

## Action Items / What Was Done
1. ✅ Aligned the root `.env` to `xhigh` (backup: `.env.bak-20261013-debate-variant-root`).
2. ✅ `load_dotenv(..., override=True)` in `signals/engine.py`, `signals/agents/debate.py`, `signals/agents/llm_router.py` — the app's `.env` now wins over inherited env.
3. ✅ Verified with the ambient stale value deliberately exported: router returned `variant after import: 'xhigh'`, LLM call → `PONG`; live debates for CRS/TILE both returned real LLM verdicts (SELL, STRONG_DISAGREEMENT).
4. ⏳ Sweep remaining `load_dotenv()` call sites (`signals/technical.py`, `signals/fundamentals.py`, `signals/catalysts.py`, `signals/macro.py`, etc.) for the same no-override semantics.
5. ⏳ Add a startup assert: log the *effective* `OPENCODE_DEBATE_MODEL#VARIANT` at engine boot so a stale value is visible in every run log.
6. ⏳ Deduplicate the two `.env` files (one owner per key) — candidate for the next system review.

## Backlinks
- [[daily/2026-10-13]] · [[lessons/2026-10-12-debate-fallback-flips-verdict]] · [[system-reviews/2026-09-05]] · [[memory/market-learning/memory]] 📊💰
