---
date_modified: 2026-06-27
title: "ValueCell × FundManager Port — 2026-06-27"
tags:
  - memory
  - learning
  - valuecell
  - deepresearch
  - sec-filings
  - edgartools
  - lancedb
  - siliconflow
  - embeddings
  - llm-router
  - sharpe-adaptive
  - fundmanager-architecture
  - value-sleeve
aliases:
  - ValueCell Adoption
---

# ValueCell × FundManager Port — 2026-06-27

## What

Ported two high-ROI ideas from [ValueCell-ai/valuecell](https://github.com/ValueCell-ai/valuecell) (10.9k★, Apache 2.0) into the FundManager pipeline, plus one independent enhancement (P2). Source: community-driven, multi-agent platform for financial applications, primarily crypto-perpetual focused.

User constraint from previous port sessions: **additive, free, analysis-improving. Keep our existing pipeline.**

## Why

ValueCell is mostly a poor fit (crypto perpetuals, leverage, 1s candles, grid trading — see "What was deliberately NOT done"). But the **non-crypto** parts contain genuinely portable patterns:

- `agents/research_agent/{core,sources,prompts,knowledge,vdb}.py` — SEC filings → LanceDB → cited answers, asset-agnostic. Fills our Value sleeve's biggest gap (documented in `[[ai-berkshire-adoption-2026-06-27]]`: "cross-validate usage 0/50, we don't have multiple sources per data point").
- `adapters/models/factory.py` — per-agent YAML config + per-fallback-provider model mapping. Matches the three-tier router doctrine in `[[CLAUDE]]`. Currently we have a single DeepSeek model with no fallback.
- `agents/common/trading/decision/prompt_based/system_prompt.py` — Sharpe-ratio-driven adaptive prompting. Idea portable; execution semantics are crypto-specific.

## What changed

### P3 — LLM Router (`signals/agents/llm_router.py`, ~430 lines, NEW)

Lifts ValueCell's per-agent provider fallback pattern in ~300 lines of stdlib + `requests` (no Agno dependency). Replaces the inline `_call_api`/`_call_opencode` plumbing in `debate.py`.

**Provider chain** (priority order, lazy-registered):
1. **opencode CLI** (`opencode-go/deepseek-v4-pro max`) — always present, the user's primary path
2. **OpenAI-compatible** (`DEBATE_LLM_API_KEY`) — if key set, e.g. Moonshot/Kimi
3. **SiliconFlow** (`SILICONFLOW_API_KEY`) — Qwen3-235B-Thinking fallback
4. **OpenRouter** (`OPENROUTER_API_KEY`) — Gemini 2.5 Flash fallback

**Features:**
- Per-call MongoDB logging → `llm_calls` collection: `{agent, provider, model, tokens_in, tokens_out, cost_usd, latency_ms, success, error}`
- Daily cost cap (`LLM_DAILY_COST_CAP_USD=10.0` default) — refuses new calls above threshold
- Lazy provider instantiation — only enabled providers are configured
- Graceful failure — every provider has try/except, all-fail returns None
- CLI: `python -m signals.agents.llm_router --prompt "test" --agent cli_test`

**Debate wiring:** `_llm_debate` now calls `call_llm(prompt, agent="debate", timeout=...)`. The old `_call_api`/`_call_opencode` functions deleted.

### P1 Phase 1a — Fundamentals (`signals/fundamentals.py`, ~480 lines, NEW)

Direct fetch + LLM-summarize of latest 10-K, 10-Q, and 8-K. Vendor ValueCell's `agents/research_agent/{sources,prompts}.py` (Apache 2.0), dropping the 3 `search_crypto_*` tools.

**Pipeline:**
1. `fetch_latest_filing(ticker, form_type)` via `edgartools>=5.40.0` (MIT) — returns metadata only
2. `fetch_filing_markdown(ticker, form_type)` — full 10-K markdown (can be 200K+ chars)
3. `extract_key_sections(markdown, form_type)` — splits into Business / Risk Factors / MD&A / Financials; truncates to `FUNDAMENTALS_SECTION_MAX_CHARS=4000` per section
4. `summarize_filing(...)` — LLM router call with structured prompt: `business_overview`, `moat_signals`, `moat_concerns`, `key_risks`, `going_concern`, `material_weakness`, `key_metrics`, `recent_material_events`
5. Persist to MongoDB `fundamental_research` keyed `(ticker, form_type, period_of_report)` with TTL: 90d/30d/7d for 10-K/10-Q/8-K

**Cost guard:** `FUNDAMENTALS_LLM_MAX_PER_RUN=10` caps LLM calls per `get_fundamental_context()` invocation.

**CLI:**
- `python -m signals.fundamentals AAPL` — show context for one ticker
- `python -m signals.fundamentals --refresh-watchlist` — cron mode: refresh all current Alpaca positions + recent signals
- Wired into `scripts/trading-cron.sh` as a new pre-step before the signal pipeline

**Prompt artifact:** `signals/agents/prompts/fundamentals_prompt.txt` — vendored routing matrix (factual→filings-first, event→8-K, exploratory→KB-first), date-mapping rules, citation contract, anti-hallucination rules, tool-call budget (max 3 per response), three response styles keyed to query type.

### P1 Phase 1b — Vector RAG (`signals/fundamentals_rag.py`, ~290 lines, NEW)

LanceDB vector store at `algo-trading/.lancedb/fundamentals/` with SiliconFlow `BAAI/bge-m3` embeddings (1024-dim, ~$0.01/M tokens).

- Section-aware chunking (Business / Risk Factors / MD&A / Financials) with overlap
- Idempotent re-ingest (deletes existing chunks for `(ticker, form_type, period)` before adding)
- `FUNDAMENTALS_RAG_ENABLED=false` default — opt-in after embeddings warm up
- Fault-tolerant: returns None and Phase 1a still works if LanceDB/embeddings unavailable
- CLI: `--ingest-ticker AAPL` to warm up; `--query "competitive moat" --ticker AAPL` to search

### P2 — Sharpe-Adaptive Debate Prompt (edit, ~80 LOC)

New `_get_strategy_health()` in `debate.py` reads:
- `execution/equity_report.compute_regime_conditional_metrics` + `compute_sharpe_ratio` (30d + 90d)
- `risk/circuit_breakers.get_state` + `check_entry_allowed` (action, size_mult, reason, vix)

New prompt block `=== STRATEGY HEALTH (self-evaluation) ===` at the top of `_build_debate_prompt`.

**Rule-based fallback effects** (deterministic, fast):
- `sharpe_30d < 0` → all persona confidences scaled by `min(1.0, max(0.7, sharpe_30d + 1.0))` (e.g. -0.5 → 0.75x; -1.0 → 0.7x)
- `max_dd_pct > 5%` → Bridgewater -0.10 (we're already hurting)
- `cb_state in {halt, kill}` → Citadel forced to HOLD with confidence ≤ 0.3 (mirrors engine entry-check)
- `sharpe_30d < -0.5` → Renaissance -0.10 (signal is suspect when in losing streak)

**LLM persona instructions** added (prompt-side, for when LLM is the path):
- Buffett/Graham: factor in SEC-sourced moat/going_concern from FUNDAMENTALS block
- Bridgewater: factor in STRATEGY HEALTH (reduce risk if our own drawdown)
- Citadel: require strong technical confirmation if CB in halt/kill
- Renaissance: treat signal as suspect if `sharpe_30d < 0`

### P1+P2 — Debate Wiring (`signals/agents/debate.py`, ~250 LOC edits)

Threaded 2 new optional params through all 4 functions:
- `run_debate(..., fundamentals_context=None, strategy_health=None)`
- `_llm_debate(..., fundamentals_context=None, strategy_health=None)`
- `_rule_based_debate(..., fundamentals_context=None, strategy_health=None)`
- `_build_debate_prompt(..., fundamentals_context=None, strategy_health=None)`

New helpers:
- `_get_fundamentals_context(ticker)` — wraps `signals.fundamentals.get_fundamental_context`
- `_get_strategy_health()` — wraps equity_report + circuit_breakers
- `_format_fundamentals_for_prompt(fctx)` — token-efficient one-line-per-section
- `_format_strategy_health_for_prompt(sh)` — compact key=value pairs

New prompt block order (top to bottom):
```
=== TRADE SIGNAL ===
=== STRATEGY HEALTH (self-evaluation) ===        [P2]
=== MARKET CONTEXT (live) ===
=== FUNDAMENTALS (SEC-sourced, cited) ===        [P1]
=== CATALYSTS (live) ===
=== NEWS (recent) ===
=== REFLECTIONS (closed-loop learning) ===
```

### Tests (`algo-trading/tests/test_valuecell_adoption.py`, ~430 lines, NEW)

31 unit tests, all passing:
- **TestLLMRouter** (9): provider chain construction, fallback, all-fail, cost estimation, timeout, HTTP error
- **TestFundamentals** (7): section extraction (8-K, 10-K, empty), format helpers, going_concern surfacing
- **TestStrategyHealth** (3): format helper with full/partial data
- **TestDebateIntegration** (7): end-to-end debate outcomes with synthetic fundamentals + strategy_health
- **TestFundamentalsRAGChunking** (5): chunk size, section detection, overlap, RAG-disabled no-op

All tests run in <1s (no MongoDB / network / LLM dependencies; pure functions where possible).

## Success metrics & rollback

| Metric | Target | Window | Rollback trigger |
|---|---|---|---|
| Value sleeve Sharpe | > 0 (currently negative per `[[ai-berkshire-adoption-2026-06-27]]`) | 90d | Worsens → `FUNDAMENTALS_ENABLED=false` |
| Cross-validate usage | ≥ 50% of Value candidates | 30d | 0/50 → wiring broken |
| Debate LLM cost per candidate | ≤ $0.75 | per cron | > $2 → lower `FUNDAMENTALS_LLM_MAX_PER_RUN` |
| LLM provider failover rate | < 5% | weekly | > 20% → primary unhealthy, swap order |
| Filing-fetch p95 latency | ≤ 8s per ticker | weekly | > 30s → extend cache or drop 8-K |
| RAG recall (Phase 1b) | Top-5 includes Risk Factors ≥ 80% | on-demand | < 50% → rechunk |

## What was deliberately NOT done

- No adoption of Agno framework (the entire ValueCell agent layer rests on it)
- No crypto/perpetual/leverage/grid execution code from ValueCell
- No Tauri/React frontend
- No replacement of cron with `core/task/temporal.py`
- No Super Agent triage layer (Telegram uses explicit commands)
- No A-share/China data sources (mandate is US equities)
- No change to existing 5-persona debate structure (only prompt enrichment)
- No change to Alpaca execution or risk framework
- No change to existing opencode CLI path (router preserves it as primary)

## Files changed summary

| File | Action | Lines |
|---|---|---|
| `algo-trading/signals/agents/llm_router.py` | create | ~430 |
| `algo-trading/signals/fundamentals.py` | create | ~480 |
| `algo-trading/signals/fundamentals_rag.py` | create | ~290 |
| `algo-trading/signals/agents/prompts/fundamentals_prompt.txt` | create (vendored) | ~150 |
| `algo-trading/signals/agents/debate.py` | edit | +250, -120 (net +130) |
| `algo-trading/tests/test_valuecell_adoption.py` | create | ~430 |
| `algo-trading/.env` | edit (new env vars: P3, P1) | +50 |
| `scripts/trading-cron.sh` | edit (fundamentals refresh step) | +15 |
| `memory/MEMORY.md` | edit (this note + index update) | +3 |
| `memory/project_cronjobs.md` | edit (new cron step) | +10 |

**Net: +1,978 lines created, ~120 lines removed, 5 new modules, 4 files edited.**

## What I'd do differently

- The 31 tests run fast but the integration test (real SEC fetch + LLM summarize) isn't covered. The CI environment doesn't have a real `SILICONFLOW_API_KEY`, so the cron run will silently skip summarization. We should add an integration smoke that runs `python -m signals.fundamentals AAPL` against a real API key during the first manual cron cycle.
- The router's MongoDB cost-cap check uses a 24h rolling window via aggregation. On the first day with cost logging, this returns 0. Should add a TODO: re-tune the cap window to 7d once we have a week of data.
- The `extract_key_sections` heuristics may miss sections in 10-Qs (which use a different section naming convention). A future refinement: detect sections by `Item N` numbering rather than name matching.

## Wikilinks

- [[fundmanager-architecture-v2-2026-06-14]] — base architecture
- [[ai-berkshire-adoption-2026-06-27]] — predecessor port (Value sleeve thesis-driven)
- [[openalice-analysis-enhancements-2026-06-02]] — earlier port (catalysts + news + FRED)
- [[reflection-learning-loop-2026-06-27]] — reflection context (now also weighed by Sharpe)
- [[MEMORY|Memory Index]]
- [[project_cronjobs|project_cronjobs]] — cron catalog (updated)
