---
date_modified: 2026-09-15
tags: [lesson, llm, debate, single-point-of-failure, agitation]
---

# Lesson: LLM single-provider outage masquerades as a debate veto

**Symptom:** On 2026-09-15, the only BUY signal of the day (TILE 0.3556) was blocked with `blocked_debate`, consensus HOLD (buy=2/hold=3, dissent=SPLIT). Looks like a legitimate thesis rejection.

**Root cause:** `signals/agents/llm_router.py:493` `_build_default_router()` appends opencode as the **only** provider because `DEBATE_LLM_API_KEY`, `SILICONFLOW_API_KEY`, and `OPENROUTER_API_KEY` are all empty in `.env`. When the local backend was unreachable 13:08–13:13, every agent failed (`All 1 LLM providers failed` for journal_lesson, fundamentals_10_k/10_q/8_k, debate). `signals/agents/debate.py` then falls back to a **rule-based** consensus, and the veto path cannot distinguish "thesis rejects" from "LLM down".

**Implication:** An infra blip produced a veto that erased the day's only candidate. Same silence on fundamentals: 10-K/10-Q/8-K summarization returned no response → fund score computed without LLM summarization.

**Fix directions:**
1. Configure at least one keyed fallback (SiliconFlow Qwen3-235B is the cheap option) so the chain has 2+ providers.
2. If all providers are down, do NOT hard-veto — skip the debate gate (or treat as HOLD-non-blocking) so infra outages don't look like thesis rejections.

**Related:** [[system-reviews/2026-09-15]], [[risk-debate-constraints-2026-08-21]], [[llm-io-ladder-2026-08-21]]