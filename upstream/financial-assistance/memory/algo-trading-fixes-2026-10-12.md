---
date_modified: 2026-10-12
tags: [algo-trading, bug-fix, debate, llm-router, variant, ai-agent, cli, infra]
aliases: [debate-variant-fix, algo-trading-fixes-2026-10-12]
---

# Algo-Trading Fixes — 2026-10-12 (Debate LLM Variant + ai.agent CLI)

## Context

The 2026-10-12 engine run (`20261012-170110-fc6f9047`) produced one BUY signal — TILE 0.3743 — and blocked it as `blocked_data` / `research_unavailable`. Cause: the multi-agent debate could not reach an LLM. Both ladder rungs returned:

```
opencode returned empty output (stderr: Error: Variant unavailable for opencode-go/muse-spark-1.3-contributor: max)
All 1 LLM providers failed for agent=debate
LLM debate unavailable for TILE — using rule-based fallback
```

The engine then set the `llm_provider_fallback` risk flag, which hard-blocks the signal (engine.py ~line 558). The block was correct — the debate gate had silently degraded — but the run was an **infrastructure failure, not a trading decision**.

## Root Cause

`algo-trading/.env` had `OPENCODE_DEBATE_VARIANT=max` left over from the previous model. The debate model was switched to `opencode-go/muse-spark-1.3-contributor` on 2026-10-09 (`.env` comment). Valid variants for that model are **minimal / low / medium / high / xhigh** — **`max` does not exist**. The router folds the variant into the model spec (`provider/model#variant`, see `signals/agents/llm_router.py` ~line 240) and the opencode CLI rejects the unknown variant, returning empty output.

Timeline consistency: 10-06 the router fix shipped (v2 CLI removed `--variant`); 10-07/10-08 debates ran live; 10-09 the model was switched; the next debate to actually execute was 10-12 → first observed failure. **A config change on 10-09 silently disabled the entry gate until 10-12.**

## Fix 1 — Debate Variant (critical)

```diff
- OPENCODE_DEBATE_VARIANT=max
+ OPENCODE_DEBATE_VARIANT=xhigh
```

- File: `algo-trading/.env` (backup: `.env.bak-20261012-debate-variant`)
- Verified 1: `opencode run --model "opencode-go/muse-spark-1.3-contributor#xhigh"` → PONG ( `#max` → `Variant unavailable` ).
- Verified 2: router smoke test `call_llm("Reply with exactly: DEBATE_OK", agent="smoke-test")` → `DEBATE_OK`.
- Verified 3: live re-run of the TILE debate → consensus **SELL**, dissent `STRONG_DISAGREEMENT`, avg_conf **0.72**, risk flags incl. `missing_sec_fundamentals`, `zero_technical_confirmation`, `tightening_macro_consumer_cyclical_exposure`.

**Trading consequence:** the block cost no fill. The rule-based fallback had voted BUY (3/2, conf 0.48); the real LLM committee voted SELL (3/2, conf 0.72). See [[trading-journal/lessons/2026-10-12-debate-fallback-flips-verdict]].

## Fix 2 — `ai.agent` CLI Non-Stream Output

`python -m ai.agent "<question>"` printed `<generator object TradingAgent._run_react at 0x…>` because the CLI's non-stream path printed `agent.run(...)`, which returns a generator.

- `ai/agent.py`: `chat()` now accepts `force_mode`; both CLI branches call `agent.chat(...)` (which iterates the generator and joins text chunks).
- Verified: CLI no longer prints a generator object.

## Still Open

| Item | Detail |
|------|--------|
| `ai.agent` / `ai.chat` credentials | `DEBATE_LLM_API_KEY` / `KIMI_API_KEY` are empty in `algo-trading/.env`; `ai/agent.py` uses the raw Moonshot path (`kimi-k2-turbo-preview`, `https://api.moonshot.cn/v1`) with no router fallback → 401. Needs a key (or re-plumb `ai/agent._call_llm` through `ai/llm_io` / `signals.agents.llm_router`). |
| SIP bars | 100% yfinance fallback (12th review) — `Alpaca bar fetch failed: subscription does not permit querying recent SIP data`. Fix: `feed='iex'` in `signals/technical.py`. |
| SEC markdown fetch | `SEC markdown fetch failed for {TICKER} 10-K/10-Q/8-K: 'NoneType' object has no attribute 'download'` → debate risk flag `missing_sec_fundamentals` de-rates every candidate's fundamental confidence. |
| graphify memory extract | `graphify extract memory --backend opencode-go` fails: `400 MissingSessionID — Request is missing x-opencode-session`. The HTTP provider path cannot call the opencode-go endpoint; use the **agent path** instead (`opencode run … "/graphify memory --update"`), which is what `scripts/trading-cron.sh` does. |
| `retain.py` consolidation | Ran OK: `python3 memory/retain.py --dir memory --consolidate` → `memory/graphify-out/consolidated.json`. |

## Lessons

1. **Validate model config against the provider's model card when switching models.** A stale `variant` value is a silent, total disablement of the debate gate — the failure surfaces as "no signal", which looks like discipline.
2. **"Fallback" is not a synonym for "weaker."** The rule-based debate can return the *opposite* verdict; never treat a fallback verdict as approval.
3. **Fail loudly at config load.** An unknown variant should abort startup, not degrade a production risk gate at runtime.

## Related

- [[trading-journal/daily/2026-10-12]] · [[trading-journal/lessons/2026-10-12-debate-fallback-flips-verdict]] · [[market-learning/memory]] · [[algo-trading-fixes-2026-06-01]] · [[fundmanager-calibration-policy]]
