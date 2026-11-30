---
date_modified: 2026-06-28
title: "QuantMind × FundManager Port — 2026-06-28"
tags:
  - memory
  - learning
  - quantmind
  - factor-research
  - arxiv
  - pymupdf
  - edgartools
  - debate-prompt
  - fundmanager-architecture
  - factor-sleeve
  - knowledge-graph
aliases:
  - QuantMind Adoption
---

# QuantMind × FundManager Port — 2026-06-28

## What

Ported the paper-ingestion subset of [`LLMQuant/quant-mind`](https://github.com/LLMQuant/quant-mind)
(1.6k★, MIT, NeurIPS 2025 GenAI in Finance Workshop) into the FundManager pipeline.
Source is a two-stage knowledge-extraction framework (extract → retrieve)
over a semantic knowledge graph with OpenAI Agents SDK workflow.

User constraint from prior port sessions: **additive, free, analysis-improving.
Keep our existing pipeline.** FundManager has no academic-paper ingestion
anywhere (`signals/`, `tools/`, `agents/` confirmed clean) — this fills the
single genuinely net-new capability gap.

## Why

The other QuantMind capabilities (SEC filings, news, RAG, LLM routing,
embeddings, knowledge graph) all **overlap** with our existing stack:
- `signals/fundamentals.py` (P1: SEC 10-K/10-Q/8-K via edgartools)
- `signals/fundamentals_rag.py` (LanceDB + bge-m3 vector RAG)
- `signals/news.py` (yfinance + VADER)
- `signals/agents/llm_router.py` (opencode → OpenAI-compat → SiliconFlow → OpenRouter)
- `signals/agents/debate.py` (5-persona multi-agent debate)

The **only** genuinely missing piece is academic research-paper ingestion →
factor/strategy discovery. Papers are slow-moving signals (perfect for the
**no-day-trading** constraint), inform single-name factor tilts (perfect
for the **no-ETF** constraint), and use only free public APIs (arXiv).

## What was kept (pure functions only — no OpenAI Agents SDK / no semantic graph)

| Source file (LLMQuant/quant-mind) | Vendored to | Lines |
|---|---|---|
| `quantmind/preprocess/fetch/arxiv.py` | `algo-trading/research/arxiv_fetcher.py` | ~170 |
| `quantmind/preprocess/format/pdf.py` | `algo-trading/research/pdf_parser.py` | ~60 |
| `quantmind/preprocess/clean.py` | `algo-trading/research/text_clean.py` | ~95 |
| `quantmind/knowledge/paper.py` (simplified) | `algo-trading/research/schema.py` | ~110 |
| `quantmind/knowledge/_flatten.py` (marker only) | (inlined in `schema.py`) | — |
| `quantmind/knowledge/_tree.py` (skipped) | — | — |

Each source file shipped two things: (a) a LangGraph/OpenAI-Agent node
tightly coupled to their `AgentState`, `call_llm`, and `output_type`
machinery; and (b) pure helper functions doing the actual math. We kept
only (b) and rewired the inputs to our own data sources (arXiv public API
+ our `llm_router`).

**MIT license preserved** in every vendored file header.

## The four ports

### P1 — Factor Research Ingestion (`algo-trading/research/`)

**Pipeline** (orchestrator: `research/orchestrator.py::refresh_recent_papers`):

```
arXiv Search (q-fin.PM, ST, CP, GN, MF, TR, EC)
  → httpx PDF download (asyncio, sync-friendly via _run_async)
    → pymupdf text extraction (PDF → text)
      → text_clean.clean_pdf_text (NFKC + ligatures + whitespace + dedupe)
        → LLM extraction via llm_router (DeepSeek V4 Pro max via opencode)
          → MongoDB factor_research collection
```

**End-to-end verified 2026-06-28**: 5 papers fetched, 4 newly extracted
(1 cached from prior run), 0 errors, 104.7s wall time, 4 LLM calls logged
to `llm_calls` collection (existing cost tracking).

**Sample extraction** (q-fin.PM 2606.26815v1, ML-driven duration):
- name: "ML-driven duration management via zero-rate curve direction forecasting"
- category: macro
- asset_class: rates
- reported_sharpe: null (not reported in paper)
- key_findings: 3 specific findings with numbers
- limitations: 2 specific limitations

**LLM gracefully handles "no tradable factor"**: pricing/methodology
papers (e.g. American options pricing, variance reduction) get
`name="(no tradable factor)"`, `category="other"`, `confidence=0.0`,
but summary is preserved. No crash, no false signal.

### P2 — Debate prompt wiring (`signals/agents/debate.py`)

New optional param threaded through 4 functions: `run_debate`,
`_rule_based_debate`, `_llm_debate`, `_build_debate_prompt`. New helpers:
- `_get_factor_research_context(ticker, signal)` — derives sector from
  `signal.sector` and style from tech/fund score dominance heuristic
- `_format_factor_research_for_prompt(fctx)` — fallback to "no recent
  arXiv papers match this setup"

**New prompt block** (between FUNDAMENTALS and CATALYSTS):

```
=== FACTOR RESEARCH (recent arXiv q-fin.* papers, cited) ===
=== macro === ML-driven duration management | signal: Forecast weekly
  zero-rate directional movements across 7 maturities... | conf=0.60
  source: arXiv:2606.26815v1
```

**Renaissance persona** (rule-based path):
- `+0.05` per matching factor with `reported_sharpe > 0.5` (capped `+0.10`)
- `-0.05` per factor with regime_notes flagging stress/crash/recession
- Risk flags surfaced inline for transparency

**LLM persona instruction** added to Renaissance:
"factor in the FACTOR RESEARCH block (recent arXiv papers — does the
trade's setup match a published factor with reported Sharpe? Watch for
factors flagging stress/crash regime sensitivity)"

### P3 — Cron job (`scripts/cron-factor-research.sh`)

Saturday 10:00 ET (14:00 UTC). `flock` non-blocking, logs to
`logs/factor-research.log`, exit-code forwarded. Cost-cap at
`FACTOR_RESEARCH_LLM_MAX_PER_RUN=8` (default), reusable
`LLM_DAILY_COST_CAP_USD=10.0` (router-enforced).

**Note**: cron entry is in `project_cronjobs.md` but NOT auto-installed
in the user's crontab — user adds manually when ready.

### P4 — CLI (`algo-trading/research/cli.py`)

Five subcommands (mutually exclusive):
- `python -m research --refresh [--days 7] [--max 20] [--dry-run]`
- `python -m research --list [--sector] [--style] [--days 30] [--limit]`
- `python -m research --show <arxiv_id>`
- `python -m research --context --sector technology --style momentum`
- `python -m research --json` (machine-readable output)

All subcommands also accept `--json` for machine consumption.

## What was deliberately NOT done

- ❌ **OpenAI Agents SDK** (`agents.Agent`, `RunHooks`, `Tool` from
  upstream) — we use our own `llm_router` (4-provider fallback, cost
  tracking, daily cap). The OpenAI SDK would be a new heavy dep and
  duplicates existing infrastructure.
- ❌ **Semantic knowledge graph** (`TreeKnowledge` + cross-document
  relations) — heavier lift, lower ROI than the paper pipeline. v1
  gets sufficient value from MongoDB + the LLM prompt injection.
- ❌ **`mind/memory` cross-step working memory** (PR6/PR7 in upstream
  roadmap, not yet shipped). Not vendoring a feature that doesn't exist
  upstream yet.
- ❌ **DOI resolution** (upstream `DoiIdentifier` raises
  NotImplementedError — not their bug, just unshipped). arXiv IDs only
  for v1.
- ❌ **Multi-source ingestion** (news, blogs, SEC filings via
  `quantmind.preprocess`). All three are already in FundManager with
  better data sources (edgartools SEC > LLM-extracted from arxiv mirror;
  yfinance news > LLM-extracted from RSS; edgartools > httpx scrape).
- ❌ **`magic.py` free-form intent resolution** — we have explicit CLI +
  `run_debate`; free-form "ask the system anything" is out of scope.
- ❌ **`trafilatura` HTML parser** — we don't ingest HTML papers (PDF only).
- ❌ **Multi-factor papers** — we extract ONE factor per paper (primary).
  Multi-factor papers are summarized in `methodology` field. Flat schema
  is enough for v1.
- ❌ **Knowledge graph cross-paper links** — each Factor is independent.
  Future v2: link by category / asset_class / cited paper.

## Constraints honored

- ✅ **No day trading** — weekly cron cadence; papers are slow-moving
  signals (30-day TTL, 24h re-extraction window). Not intraday.
- ✅ **No ETF holdings** — factors inform single-name selection.
  No sector ETF, no SPY, no factor ETF. All paper recommendations are
  applied to individual stock selection via the existing sleeves.
- ✅ **No new vendor** — arXiv public API (free, no auth); pymupdf
  (vendored, not a SaaS); existing `llm_router` (opencode primary,
  no new keys). yfinance not used by this module.
- ✅ **No auto-execution** — output is context for the debate prompt;
  no new order paths. The Renaissance adjustment shifts confidence
  ±0.10 at most; existing engine entry-check still gates every BUY.
- ✅ **MIT license preserved** — attribution in every vendored file
  header + this memory note.
- ✅ **Daily cost cap** — `FACTOR_RESEARCH_LLM_MAX_PER_RUN=8` per cron
  + `LLM_DAILY_COST_CAP_USD=10.0` global (existing router enforcement).

## Success metrics & rollback

| Metric | Target | Window | Rollback trigger |
|---|---|---|---|
| Cron exit code | 0 | weekly | >50% non-zero in 4 weeks → disable (`FACTOR_RESEARCH_ENABLED=false`) |
| LLM calls per cron | ≤ 8 | per run | > 12 → lower `FACTOR_RESEARCH_MAX_RESULTS` |
| Debate prompt size | ≤ +1500 chars | per signal pass | > +3000 → reduce to top-3 factors (not 5) |
| Renaissance confidence shift | ≤ ±0.10 | per signal | Out-of-range → re-check factor parsing |
| Value/Momentum sleeve Sharpe | no regression | 90d | Sharpe worsens > 10% → disable factor block via `FACTOR_RESEARCH_ENABLED=false` |
| Cron wall time | ≤ 5 min | per run | > 10 min → reduce `--max 20` to `--max 10` |

## Test coverage

47 unit tests in `algo-trading/tests/test_quantmind_adoption.py`:

| Test class | Tests | Coverage |
|---|---|---|
| `TestArxivIdParsing` | 8 | modern/legacy/URL/empty |
| `TestTextClean` | 8 | NFKC, ligatures, quotes, dashes, whitespace, dedupe |
| `TestPdfParser` | 2 | empty bytes, invalid bytes |
| `TestFactorExtraction` | 10 | JSON parsing, error paths, no-text, LLM cap, safe-helpers |
| `TestFormatFactorsForDebate` | 3 | empty, one factor, cap at 5 |
| `TestStorage` | 4 | mock MongoDB, sector filter, disabled, with-factors |
| `TestDebateWiring` | 4 | signature, factor boost, regime penalty, formatter |
| `TestOrchestrator` | 4 | happy path, cache skip, dry run, error recovery |
| `TestSchema` | 4 | construction, invalid category, paper card, extra=forbid |

All 47 pass in <0.7s. Combined with existing test suites:
- `test_valuecell_adoption`: 31 pass
- `test_ai_hedge_fund_adoption`: 45 pass
- `test_quantmind_adoption`: 47 pass
- **Total: 123 tests passing**

Pure-function tests where possible (no MongoDB / no network / no LLM).
Integration smoke (real arXiv + real LLM) verified manually 2026-06-28.

Run: `.venv/bin/python -m tests.test_quantmind_adoption`

## File changes summary

| File | Action | LOC |
|---|---|---|
| `algo-trading/research/__init__.py` | create | ~75 |
| `algo-trading/research/__main__.py` | create | ~5 |
| `algo-trading/research/schema.py` | create | ~115 |
| `algo-trading/research/arxiv_fetcher.py` | create (vendored MIT) | ~175 |
| `algo-trading/research/pdf_parser.py` | create (vendored MIT) | ~65 |
| `algo-trading/research/text_clean.py` | create (vendored MIT) | ~100 |
| `algo-trading/research/extractor.py` | create | ~270 |
| `algo-trading/research/storage.py` | create | ~240 |
| `algo-trading/research/orchestrator.py` | create | ~155 |
| `algo-trading/research/cli.py` | create | ~135 |
| `algo-trading/tests/test_quantmind_adoption.py` | create | ~600 |
| `algo-trading/signals/agents/debate.py` | edit (factor_research_context param) | +85 |
| `algo-trading/.env` | edit (7 new env vars) | +14 |
| `scripts/cron-factor-research.sh` | create | ~30 |
| `memory/MEMORY.md` | edit (index updated) | +5 |
| `memory/project_cronjobs.md` | edit (new cron section) | +35 |

**Net: ~1,820 lines created, ~85 lines added to debate.py, ~54 lines added to memory/configs.**

## What I'd do differently

- The `arxiv` Python lib's `arxiv_id` extraction has subtle differences
  from upstream (we use the regex pattern but the `entry_id` field has a
  full URL prefix). The `extract_arxiv_id` handles this correctly, but
  if we later need to handle old-style arXiv IDs (7-digit like
  `cond-mat/0102001`), we may need to extend the test surface.
- The `factor_research_context` filter on `sector` is substring match
  against `(name + signal_construction + universe + summary + methodology)`.
  This works for the current macro/duration factor (matches "rates" / "macro")
  but may need semantic similarity via LanceDB RAG in v2 for finer filtering.
  v1 is fine because the LLM prompt asks the persona to interpret
  relevance — the substring filter is a coarse pre-filter, not the only
  signal.
- The 24h LLM cost cap (`LLM_DAILY_COST_CAP_USD=10.0`) is global. The
  factor research cron + thesis review cron + daily trading cron all
  share it. If factor research costs climb, we may want a per-agent
  sub-cap. For v1 the 8-call-per-run cap is sufficient.
- The current `_get_factor_research_context` heuristic
  (`abs(tech) > abs(fund)` → "momentum" style) is crude. A better v2
  would derive style from the actual signal sleeve
  (signal.get("sleeve") or signal.get("factors_used")).

## Wikilinks

- [[fundmanager-architecture-v2-2026-06-14]] — base architecture
- [[fundmanager-full-rebuild-2026-06-14]] — sleeve framework
- [[ai-hedge-fund-adoption-2026-06-28]] — previous port (intrinsic value, tail risk, sizing)
- [[ai-berkshire-adoption-2026-06-27]] — prior value-investing port
- [[valuecell-deepresearch-adoption-2026-06-27]] — prior LLM router + RAG port
- [[openalice-analysis-enhancements-2026-06-02]] — earlier analysis port
- [[MEMORY|Memory Index]]
- [[project_cronjobs|project_cronjobs]] — cron catalog (updated)

## References

- Source: https://github.com/LLMQuant/quant-mind (1.6k★, MIT, master 2026-06-28)
- Paper: "Quant-Mind" accepted to NeurIPS 2025 GenAI in Finance Workshop
- License: MIT — preserved with attribution in every vendored file
