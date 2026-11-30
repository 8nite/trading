---
date_modified: 2026-10-13
tags: [algo-trading, bug-fix, env-hygiene, config-precedence, debate, llm-router, infra]
aliases: [debate-env-precedence-fix, algo-trading-fixes-2026-10-13]
---

# Algo-Trading Fixes — 2026-10-13 (Root .env Overriding App .env + Debate Outage Day 2)

## Context

The 2026-10-13 engine run (`20261013-170046-06a456fe`) produced 2 BUY signals — CRS 0.3701 (Industrials) and TILE 0.3810 (Consumer Cyclical) — and blocked both as `blocked_data` / `research_unavailable`. The debate had again fallen to the rule-based fallback (`llm_provider_fallback`), **the day after the same failure was "fixed"** in [[algo-trading-fixes-2026-10-12]].

```
opencode returned empty output (stderr: Error: Variant unavailable for opencode-go/muse-spark-1.3-contributor: max)
LLM debate unavailable for {CRS,TILE} — using rule-based fallback
```

## Root Cause (why yesterday's fix didn't hold)

Two layers combined into a silent override:

1. **Config duplication.** The ROOT `/home/herbert/financial-assistance/.env` ALSO carries `OPENCODE_DEBATE_VARIANT=max` (stale). The cron wrapper chain (`fm-brief.sh` → `ai-team-common.sh:ai_load_env`) sources the root `.env` with `set -a` **before** `trading-cron.sh` sources `algo-trading/.env` — so the stale value was already exported into the process environment.
2. **dotenv precedence semantics.** `load_dotenv()` defaults to `override=False`: it **refuses to replace keys already present in `os.environ`**. `algo-trading/.env` (`xhigh`) loaded but could not correct the exported `max`.

Net: the app's own config file was silently demoted to a no-op for any key already in the ambient environment. Interactive verification on 10-12 passed (fresh shell had no ambient value); cron always had one.

## Fix

1. **Align the root `.env`**: `OPENCODE_DEBATE_VARIANT=max → xhigh` (backup `.env.bak-20261013-debate-variant-root`).
2. **Make the app's `.env` authoritative** — `load_dotenv(..., override=True)` in all production modules:
   `signals/engine.py`, `signals/agents/debate.py`, `signals/agents/llm_router.py`, `signals/technical.py`, `signals/macro.py`, `signals/cross_asset.py`, `signals/fundamentals.py`, `signals/fundamentals_rag.py`, `signals/catalysts.py`, `ai/decision_journal.py`, `execution/risk.py`, `execution/orders.py`, `etl/candidates.py`, `reflection.py`, `db/mongo.py` (all compile-verified).
   (`scripts/review_*.py` and test fixtures intentionally left alone.)
3. **Verified under adversarial conditions** — deliberately exported the stale value first:
   - Router import → `variant after import: 'xhigh'`; `call_llm("…PONG")` → `PONG`.
   - Live signal-pass re-run (`20261013-171235-6ef1cd13`) → **real LLM debates**: **CRS → SELL (0/2/3, conf 0.68, STRONG_DISAGREEMENT)**, **TILE → SELL (0/2/3, conf 0.73, STRONG_DISAGREEMENT)** — both vetoed. The block cost no fill (the fallback had said BUY 0.48 on TILE).

## Trading Consequence

No fills either way — but the gate that protects capital was silently down for the second consecutive session. With the fix, the engine's only candidates were **rejected by the real committee**, confirming the selectivity regime. See [[trading-journal/lessons/2026-10-13-root-env-overrides-app-env]] and [[trading-journal/daily/2026-10-13]].

## Still Open

| Item | Detail |
|------|--------|
| Two `.env` files | Root and `algo-trading/.env` duplicate ~8 keys. One owner per key (or delete the app-owned keys from the root file). Candidate for the next system review. |
| Effective-config logging | Log the effective `OPENCODE_DEBATE_MODEL#VARIANT` at engine boot so a stale value is visible in every run log. |
| News-attribution noise | CRS news score 0.1885 came from ATI/miner articles matched by the pipeline (`news=0.1885` on a 0.32 base); TILE news single-source PR. Ticket-matching quality item. |
| `retain.py` consolidation | Re-run after this batch: `python3 memory/retain.py --dir memory --consolidate`. |
| Carried from 10-12 | SIP/`feed='iex'` (13th review), SEC markdown fetch `NoneType.download`, empty `DEBATE_LLM_API_KEY`, root-graph wiki index staleness. |

## Lessons

1. **A fix isn't done until the *process environment* agrees** — verify via the real entry point (`python main.py`), not a clean interactive shell.
2. **Duplicated config keys are a precedence hazard.** `source` is last-wins; `dotenv` is first-wins. Mixing them picks an arbitrary winner.
3. **Config loaders must be authoritative over ambient env** in cron-driven systems, or every wrapper that exports env becomes a silent config editor.

## Related

- [[trading-journal/daily/2026-10-13]] · [[trading-journal/lessons/2026-10-13-root-env-overrides-app-env]] · [[algo-trading-fixes-2026-10-12]] · [[trading-journal/lessons/2026-10-12-debate-fallback-flips-verdict]] · [[bash-cron-env-prefix-bug-2026-07-20]] · [[market-learning/memory]]
